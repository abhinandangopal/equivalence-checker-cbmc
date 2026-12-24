int min_index(int a[], int n)
{
  int best = 0;
  int i;
  if (n <= 0)
    return -1;
  {
    i = 1;
    while (i < n)
    {
      if (a[i] < a[best])
        best = i;
      i++;
    }

  }
  return best;
}


