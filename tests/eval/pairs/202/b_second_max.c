int second_max(int a[], int n)
{
  int first = -10000;
  int second = -10000;
  int i;
  for (i = 0; n > i; i++)
  {
    if (first < a[i])
    {
      second = first;
      first = a[i];
    }
    else
      if ((second < a[i]) && (first > a[i]))
    {
      second = a[i];
    }
  }

  return second;
}


