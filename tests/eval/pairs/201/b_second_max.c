int second_max(int a[], int n)
{
  int first = -10000;
  int second = -10000;
  int i;
  {
    i = 0;
    while (i < n)
    {
      if (a[i] > first)
      {
        second = first;
        first = a[i];
      }
      else
        if ((a[i] > second) && (a[i] < first))
      {
        second = a[i];
      }
      i++;
    }

  }
  return second;
}


