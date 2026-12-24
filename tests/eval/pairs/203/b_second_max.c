int second_max(int a[], int n)
{
  int first = -10000;
  int second = -10000;
  int i;
  for (i = 0; i < n; i++)
  {
    if (!(a[i] > first))
      if (!((a[i] > second) && (a[i] < first)))
    {
    }
    else
    {
      second = a[i];
    }
    else
    {
      second = first;
      first = a[i];
    }
  }

  return second;
}


